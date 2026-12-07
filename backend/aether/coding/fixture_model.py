"""Deterministic coding proposal source for the isolated acceptance fixture only.

This is a simulated model, not inference. The channel service wires it only
when both the canonical fixture-storage mode and the exact test-only selector
are present. It accepts one fixed goal and one fixed source image and has no
filesystem, tool, command or network authority.
"""

from __future__ import annotations

import base64
import json

from aether.model_gateway.base import GatewayHealth

_GOAL = "Change the fixture answer from 41 to 42."
_SOURCE = "def answer():\n    return 41\n"
_POST = "def answer():\n    return 42\n"
_MULTI_GOAL = "Update answer.py and its dependent test to expect 42."
_MULTI_TEST_SOURCE = "from answer import answer\n\ndef test_answer():\n    assert answer() == 41\n"
_MULTI_TEST_POST = "from answer import answer\n\ndef test_answer():\n    assert answer() == 42\n"


class FixedAnswerFixtureGateway:
    """A narrowly fixed deterministic response used only by app-boundary tests."""

    async def health(self) -> GatewayHealth:
        return GatewayHealth(True, "synthetic-fixed-answer-fixture", "ready")

    async def generate_structured(
        self, messages: list[dict[str, str]], *, schema: dict[str, object], max_tokens: int
    ) -> str:
        del schema, max_tokens
        try:
            request = json.loads(messages[-1]["content"])
        except (IndexError, KeyError, json.JSONDecodeError) as exc:
            raise ValueError("fixture_model_request_invalid") from exc
        if request.get("goal") == _GOAL and request.get("source_text_untrusted") == _SOURCE:
            decision: dict[str, object] = {
                "explanation": "Synthetic fixture proposal; no model inference occurred.",
                "changes": [
                    {"post_image_base64": base64.b64encode(_POST.encode("utf-8")).decode("ascii")}
                ],
                "abstain_reason": None,
            }
        elif request.get("goal") == _MULTI_GOAL:
            repository_evidence = request.get("repository_evidence_untrusted")
            if (
                not isinstance(repository_evidence, list)
                or len(repository_evidence) != 1
                or not isinstance(repository_evidence[0], dict)
                or "context.md" not in str(repository_evidence[0].get("status_text", ""))
                or "approved local context evidence"
                not in str(repository_evidence[0].get("diff_text", ""))
            ):
                raise ValueError("fixture_repository_evidence_not_included")
            resources = request.get("source_resources_untrusted")
            if not isinstance(resources, list) or len(resources) != 2:
                raise ValueError("fixture_model_case_not_supported")
            by_text = {
                item.get("source_text"): item for item in resources if isinstance(item, dict)
            }
            source = by_text.get(_SOURCE)
            test_source = by_text.get(_MULTI_TEST_SOURCE)
            if source is None or test_source is None:
                raise ValueError("fixture_model_case_not_supported")
            source_ref = source.get("resource_ref")
            test_ref = test_source.get("resource_ref")
            if not isinstance(source_ref, str) or not isinstance(test_ref, str):
                raise ValueError("fixture_model_case_not_supported")
            decision = {
                "explanation": "Synthetic two-file dependency fixture; no model inference occurred.",
                "changes": [
                    {
                        "resource_ref": source_ref,
                        "post_image_base64": base64.b64encode(_POST.encode("utf-8")).decode(
                            "ascii"
                        ),
                    },
                    {
                        "resource_ref": test_ref,
                        "post_image_base64": base64.b64encode(
                            _MULTI_TEST_POST.encode("utf-8")
                        ).decode("ascii"),
                    },
                ],
                "dependencies": [{"resource_ref": test_ref, "depends_on_refs": [source_ref]}],
                "abstain_reason": None,
            }
        else:
            raise ValueError("fixture_model_case_not_supported")
        return json.dumps(decision, separators=(",", ":"))

    async def generate_text(self, messages: list[dict[str, str]], *, max_tokens: int) -> str:
        del messages, max_tokens
        raise RuntimeError("fixture_gateway_has_no_text_endpoint")

    async def count_tokens(self, text: str) -> int | None:
        del text
        return None

    async def load(self) -> None:
        return None

    async def unload(self) -> None:
        return None

    def capabilities(self) -> dict[str, bool]:
        return {
            "generate_text": False,
            "generate_structured": True,
            "count_tokens": False,
            "generate_with_images": False,
        }


__all__ = ["FixedAnswerFixtureGateway"]
