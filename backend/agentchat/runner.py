"""AgentRunner — the provider-neutral agentic loop.

Drives a manual tool-calling loop over the `agentchat.providers` interface;
never imports a provider SDK directly. Runs synchronously in a worker
thread; events flow to the async SSE view through an EventBridge.

House rule: no mocked LLM — a missing provider key raises
ProviderNotConfigured loudly.
"""

from __future__ import annotations

import json
import logging
import time
import uuid as uuid_mod

from django.conf import settings

from accounts.services import check_daily_budget, get_or_create_profile, record_usage
from agentchat.bridge import EventBridge
from agentchat.context import build_context_block
from agentchat.models import ChatMessage, ChatThread
from agentchat.prompts import SYSTEM_PROMPT
from agentchat.providers import (
    Provider,
    default_model_for,
    get_provider,
    infer_provider,
)
from agentchat.providers.base import (
    ProviderAPIError,
    ToolCall,
    Usage,
    cost_millicents,
    text_block,
    tool_result_block,
    tool_uses_in,
)
from agentchat.providers.base import cancelled_tool_results as _cancelled_tool_results
from agentchat.providers.base import extract_text as _extract_text
from agentchat.providers.base import strip_cache_control as _strip_cache_control
from agentchat.providers.base import strip_context_blocks as _strip_context_blocks
from agentchat.providers.base import truncate_history as _truncate_history
from agentchat.tools import ALL_TOOLS, ToolContext, set_tool_context
from core.exceptions import BudgetExceeded, SchedulliniError
from planning import services
from planning.engine import engine_for
from planning.models import PlanEvent

log = logging.getLogger(__name__)

# Back-compat re-exports (tests import these helpers from the runner).
__all__ = ["AgentRunner", "_cancelled_tool_results", "_extract_text", "_strip_cache_control"]

_TOOL_PREVIEW_CHARS = 800


def resolve_model_and_provider_name(thread_model: str) -> tuple[str, str]:
    model = thread_model or settings.AGENT_MODEL
    if model:
        return model, infer_provider(model)
    name = settings.LLM_PROVIDER
    return default_model_for(name), name




class AgentRunner:
    def __init__(self, thread: ChatThread, bridge: EventBridge):
        self.thread = thread
        self.bridge = bridge
        self.turn_id = uuid_mod.uuid4().hex[:16]

    # -- public entry (called via bridge.run_in_worker) ------------------------

    def run_turn(self, user_text: str) -> None:
        try:
            self._run_turn_inner(user_text)
        except SchedulliniError as e:
            if not self.bridge.closed:
                self.bridge.emit_type("error", e.to_dict())
        except ProviderAPIError as e:
            log.exception("provider API error")
            if not self.bridge.closed:
                self.bridge.emit_type(
                    "error",
                    {"error": "provider_error", "message": e.message or "model API error"},
                )
        except Exception:
            log.exception("agent turn crashed")
            if not self.bridge.closed:
                self.bridge.emit_type(
                    "error", {"error": "internal_error", "message": "the agent hit an internal error"}
                )
        finally:
            ChatThread.objects.filter(pk=self.thread.pk).update(run_active=False)

    # -- the loop --------------------------------------------------------------

    def _run_turn_inner(self, user_text: str) -> None:
        user_id = str(self.thread.user_id)
        check_daily_budget(user_id)

        model, provider_name = resolve_model_and_provider_name(self.thread.model)
        provider = get_provider(provider_name)
        effort = settings.AGENT_EFFORT or provider.default_effort

        profile = get_or_create_profile(user_id)
        plan = services.get_active_plan(user_id)
        note = ""
        try:
            req_set, fallback = services.requirement_set_for(profile)
            engine = engine_for(req_set, plan=plan, profile=profile)
            if fallback:
                note = services.catalog_year_note(profile, req_set, fallback)
        except SchedulliniError:
            # No major / no requirement data yet: this turn's job is onboarding.
            engine = _onboarding_engine()

        state = services.board_state_for(plan, profile)
        thread_messages = list(self.thread.messages.all())
        recent_manual_edits = _recent_manual_edits(plan, thread_messages)
        context_block = build_context_block(
            profile, plan, state, engine, catalog_year_note=note, recent_manual_edits=recent_manual_edits
        )

        # truncate_history groups by turn_id, not row/role.
        tagged = [
            {"role": m.role, "content": _strip_cache_control(m.raw), "turn_id": m.turn_id}
            for m in thread_messages
        ]
        history = [
            {"role": m["role"], "content": _strip_context_blocks(m["content"])}
            for m in _truncate_history(tagged, max_chars=settings.AGENT_HISTORY_MAX_CHARS)
        ]
        new_user_content = [text_block(context_block), text_block(user_text)]
        messages: list[dict] = history + [{"role": "user", "content": new_user_content}]
        # Count distinct turn_ids, not rows — one turn spans several rows.
        distinct_turns = len({m.turn_id for m in thread_messages if m.turn_id})
        long_context = distinct_turns > settings.AGENT_CONTEXT_EDIT_AFTER_TURNS

        set_tool_context(
            ToolContext(
                user_id=user_id, turn_id=self.turn_id, emit=self.bridge.emit_type, engine=engine,
                catalog_year_note=note,
            )
        )
        tools_by_name = {t.name: t for t in ALL_TOOLS}

        self.bridge.emit_type("message_start", {"turn_id": self.turn_id, "model": model, "provider": provider.name})

        totals = {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0}
        new_records: list[ChatMessage] = [
            ChatMessage(thread=self.thread, role="user", raw=new_user_content,
                        display_text=user_text, turn_id=self.turn_id)
        ]
        iterations = 0
        stop_reason = "end_turn"
        final_text = ""
        pending_tool_uses: list[dict] = []
        turn_started = time.monotonic()

        while True:
            iterations += 1
            result = provider.stream_turn(
                model=model,
                system=SYSTEM_PROMPT,
                messages=messages,
                tools=ALL_TOOLS,
                max_tokens=settings.AGENT_MAX_TOKENS,
                effort=effort,
                long_context=long_context,
                on_text_delta=lambda t: self.bridge.emit_type("text_delta", {"text": t}),
            )

            totals["in"] += result.usage.input_tokens
            totals["out"] += result.usage.output_tokens
            totals["cache_read"] += result.usage.cache_read
            totals["cache_write"] += result.usage.cache_write
            stop_reason = result.stop_reason or stop_reason

            assistant_blocks = result.assistant_blocks
            text = _extract_text(assistant_blocks)
            if text:
                final_text = text
            messages.append({"role": "assistant", "content": assistant_blocks})
            new_records.append(
                ChatMessage(thread=self.thread, role="assistant", raw=assistant_blocks, display_text=text,
                            turn_id=self.turn_id,
                            usage={"input_tokens": result.usage.input_tokens,
                                   "output_tokens": result.usage.output_tokens,
                                   "cache_read_input_tokens": result.usage.cache_read})
            )

            for tc in result.tool_calls:
                self.bridge.emit_type("tool_start", {"tool": tc.name, "id": tc.id, "input": tc.input})

            if self.bridge.cancelled:
                stop_reason = "cancelled"
                pending_tool_uses = tool_uses_in(assistant_blocks)
                break
            if not result.tool_calls:
                break
            if iterations >= settings.AGENT_MAX_ITERATIONS:
                stop_reason = "max_iterations"
                pending_tool_uses = tool_uses_in(assistant_blocks)
                break
            if time.monotonic() - turn_started > settings.AGENT_TURN_TIMEOUT_SECONDS:
                # Wall-clock cap independent of iteration count.
                stop_reason = "timeout"
                pending_tool_uses = tool_uses_in(assistant_blocks)
                break
            try:
                # Mid-turn budget check; projected adds this turn's tokens so far.
                check_daily_budget(user_id, projected=totals["in"] + totals["out"])
            except BudgetExceeded:
                stop_reason = "budget_exhausted"
                pending_tool_uses = tool_uses_in(assistant_blocks)
                self.bridge.emit_type(
                    "error",
                    {"error": "budget_exhausted", "message": "daily token budget reached mid-turn; stopping here"},
                )
                break

            tool_result_blocks: list[dict] = []
            for tc in result.tool_calls:
                content, is_error = self._execute_tool(tools_by_name, tc)
                preview = content
                if isinstance(preview, str) and len(preview) > _TOOL_PREVIEW_CHARS:
                    preview = preview[:_TOOL_PREVIEW_CHARS] + "…"
                self.bridge.emit_type("tool_result", {"id": tc.id, "content": preview, "is_error": is_error})
                tool_result_blocks.append(tool_result_block(tc.id, content, is_error))
            messages.append({"role": "user", "content": tool_result_blocks})
            new_records.append(
                ChatMessage(thread=self.thread, role="user", raw=tool_result_blocks, display_text="",
                            turn_id=self.turn_id)
            )

        if pending_tool_uses:
            # Keep transcript valid: give unanswered tool_use blocks error results.
            repair = _cancelled_tool_results(pending_tool_uses, stop_reason)
            for block in repair:
                self.bridge.emit_type(
                    "tool_result", {"id": block["tool_use_id"], "content": block["content"], "is_error": True}
                )
            new_records.append(
                ChatMessage(thread=self.thread, role="user", raw=repair, display_text="", turn_id=self.turn_id)
            )

        ChatMessage.objects.bulk_create(new_records)

        cost = cost_millicents(
            provider, model, Usage(totals["in"], totals["out"], totals["cache_read"], totals["cache_write"])
        )
        ChatThread.objects.filter(pk=self.thread.pk).update(
            tokens_in=self.thread.tokens_in + totals["in"],
            tokens_out=self.thread.tokens_out + totals["out"],
            cost_millicents=self.thread.cost_millicents + cost,
        )
        record_usage(user_id, totals["in"], totals["out"], cost)

        suggestions = self._quick_replies(provider, final_text) if stop_reason == "end_turn" else []
        if suggestions:
            self.bridge.emit_type("suggestions", {"kind": "quick_replies", "options": suggestions})
        if not self.thread.title:
            self._set_title(provider, user_text)

        self.bridge.emit_type(
            "message_end",
            {
                "turn_id": self.turn_id,
                "stop_reason": stop_reason,
                "iterations": iterations,
                "usage": {
                    "input_tokens": totals["in"],
                    "output_tokens": totals["out"],
                    "cache_read_input_tokens": totals["cache_read"],
                    "cache_creation_input_tokens": totals["cache_write"],
                    "cost_millicents": cost,
                },
            },
        )
        log.info(
            "turn_end",
            extra={
                "turn_id": self.turn_id,
                "stop_reason": stop_reason,
                "iterations": iterations,
                "duration_ms": round((time.monotonic() - turn_started) * 1000, 1),
                "tokens_in": totals["in"],
                "tokens_out": totals["out"],
                "cost_millicents": cost,
                "model": model,
                "provider": provider.name,
            },
        )

    # -- tool execution --------------------------------------------------------

    def _execute_tool(self, tools_by_name: dict, tc: ToolCall) -> tuple[str, bool]:
        """Run one tool. Tools handle their own domain errors (is_error stays
        False); an unexpected raise or unknown tool becomes an is_error result.

        Logs one structured line per call (tool, duration_ms, is_error, turn_id)."""
        started = time.monotonic()
        spec = tools_by_name.get(tc.name)
        if spec is None:
            result = (json.dumps({"error": "unknown_tool", "message": f"no tool named {tc.name!r}"}), True)
        else:
            try:
                result = (spec.func(**(tc.input or {})), False)
            except Exception as e:  # a tool crashing must not kill the turn
                log.exception("tool %s crashed", tc.name)
                result = (json.dumps({"error": "tool_error", "message": str(e)[:200]}), True)
        _content, is_error = result
        log.info(
            "tool_call",
            extra={
                "tool": tc.name,
                "duration_ms": round((time.monotonic() - started) * 1000, 1),
                "is_error": is_error,
                "turn_id": self.turn_id,
            },
        )
        return result

    # -- side jobs (cheap side model) ------------------------------------------

    def _side_model(self, provider: Provider) -> str:
        side = settings.AGENT_SIDE_MODEL
        if side and infer_provider(side) == provider.name:
            return side
        return provider.default_side_model

    def _record_side_job_usage(self, provider: Provider, model: str, usage: Usage) -> None:
        # Side-job usage counts toward the daily budget too.
        cost = cost_millicents(provider, model, usage)
        record_usage(str(self.thread.user_id), usage.input_tokens, usage.output_tokens, cost)

    def _quick_replies(self, provider: Provider, assistant_text: str) -> list[str]:
        if not assistant_text:
            return []
        try:
            model = self._side_model(provider)
            text, usage = provider.complete(
                model=model,
                max_tokens=150,
                system="Suggest up to 3 short follow-up replies (max 6 words each) a student might tap next. "
                "Output one per line, no numbering, no quotes. Output nothing if no follow-up makes sense.",
                user_text=assistant_text[:2000],
            )
            self._record_side_job_usage(provider, model, usage)
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            return lines[:3]
        except Exception:  # side job — never break the turn
            log.warning("quick-reply side job failed", exc_info=True)
            return []

    def _set_title(self, provider: Provider, user_text: str) -> None:
        try:
            model = self._side_model(provider)
            text, usage = provider.complete(
                model=model,
                max_tokens=30,
                system="Write a 2-5 word title for this conversation. Output only the title.",
                user_text=user_text[:1000],
            )
            self._record_side_job_usage(provider, model, usage)
            title = text.strip()[:120]
            if title:
                ChatThread.objects.filter(pk=self.thread.pk).update(title=title)
                self.thread.title = title
        except Exception:
            log.warning("title side job failed", exc_info=True)


def _recent_manual_edits(plan, thread_messages: list[ChatMessage]) -> list[PlanEvent]:
    """actor="user" PlanEvents since this thread's last message. A new
    thread has no cutoff. Capped at 10, returned oldest-first."""
    last_message_at = thread_messages[-1].created_at if thread_messages else None
    qs = PlanEvent.objects.filter(plan=plan, actor="user")
    if last_message_at is not None:
        qs = qs.filter(created_at__gt=last_message_at)
    return list(qs.order_by("-created_at")[:10])[::-1]


def _onboarding_engine():
    """Engine over an empty requirement set for students with no major yet:
    catalog tools work, requirement tools answer 'set your major first'."""
    from planning.engine import CatalogIndex, RequirementEngine

    class _EmptyReqSet:
        total_credits = 128
        pk = None

        class _Empty:
            @staticmethod
            def all():
                return []

        requirements = _Empty()

    return RequirementEngine(_EmptyReqSet(), CatalogIndex.from_db())  # type: ignore[arg-type]
