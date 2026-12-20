"""Contrôle visuel HOCS : verdict de Gemini sur la vidéo finale."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from jarvis_core.llm.gemini import GeminiProvider
from jarvis_core.tiktok_studio import review
from jarvis_core.tiktok_studio.projects import ProjectConfig
from jarvis_core.tiktok_studio.review import ReviewUnavailable, VideoReviewer
from jarvis_core.tiktok_studio.video_checks import TechnicalReport

GRAVE = {"timestamp": "0:12", "severity": "grave", "description": "Texture rose"}
MINOR = {"timestamp": "0:20", "severity": "mineur", "description": "Léger scintillement"}


class FakeProvider:
    """Rejoue une liste de réponses ; une exception est levée telle quelle."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    async def analyze_media(self, file_path: Path, prompt: str, **kwargs: Any) -> str:
        self.calls.append({"file": file_path, "prompt": prompt, **kwargs})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)


@pytest.fixture(autouse=True)
def frames(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_frames(path: Path, out_dir: Path, **_: Any) -> list[tuple[float, Path]]:
        return [(12.0, out_dir / "000.jpg")]

    async def fake_copy(path: Path, target: Path) -> Path:
        return target

    monkeypatch.setattr(review, "extract_frames", fake_frames)
    monkeypatch.setattr(review, "make_light_copy", fake_copy)


async def verdict(provider: FakeProvider, tmp_path: Path, **project: Any):
    reviewer = VideoReviewer(lambda: provider, retry_delays_s=(0,))
    config = ProjectConfig(id="a", path=tmp_path, name="A", **project)
    report = TechnicalReport(hints=["Image noire à 0:41"], duration_s=60)
    return await reviewer.review(tmp_path / "v.mp4", config, report)


async def test_clean_video_passes_with_neon(tmp_path: Path) -> None:
    provider = FakeProvider({"verdict": "PASS", "defects": []})
    result = await verdict(provider, tmp_path)
    assert (result.passed, result.defects, result.model) == (True, [], "gemini-4-neon")
    call = provider.calls[0]
    assert call["thinking_mode"] == "medium"
    assert call["extra_parts"][0][0].endswith("0:12")
    assert call["file"] != tmp_path / "v.mp4", "l'original est trop lourd à envoyer"


async def test_minor_defects_pass_even_if_verdict_is_fail(tmp_path: Path) -> None:
    result = await verdict(FakeProvider({"verdict": "FAIL", "defects": [MINOR]}), tmp_path)
    assert result.passed is True
    assert len(result.defects) == 1


async def test_grave_defect_fails_even_if_verdict_is_pass(tmp_path: Path) -> None:
    result = await verdict(FakeProvider({"verdict": "PASS", "defects": [GRAVE]}), tmp_path)
    assert result.passed is False
    assert result.defects[0].timestamp == "0:12"


async def test_falls_back_to_hydrogen(tmp_path: Path) -> None:
    provider = FakeProvider(RuntimeError("503"), {"verdict": "PASS", "defects": []})
    assert (await verdict(provider, tmp_path)).model == "gemini-4-hydrogen"


@pytest.mark.parametrize(
    "answer",
    ["La vidéo est super !", "", {"verdict": "FAIL", "defects": []}, {"defects": []}, [1],
     {"verdict": "PASS", "defects": [{"timestamp": "0:01"}]}],
)  # fmt: skip
async def test_unusable_answers_are_unavailable_never_passed(tmp_path: Path, answer: Any) -> None:
    provider = FakeProvider(*[answer] * 4)
    with pytest.raises(ReviewUnavailable):
        await verdict(provider, tmp_path)
    assert len(provider.calls) == 4


async def test_missing_provider_is_unavailable(tmp_path: Path) -> None:
    reviewer = VideoReviewer(lambda: None, retry_delays_s=())
    with pytest.raises(ReviewUnavailable):
        await reviewer.review(
            tmp_path / "v.mp4", ProjectConfig("a", tmp_path, "A"), TechnicalReport()
        )


async def test_prompt_contains_project_checks_and_hints(tmp_path: Path) -> None:
    provider = FakeProvider({"verdict": "PASS", "defects": []})
    await verdict(provider, tmp_path, checks=("visages lisibles",))
    assert "visages lisibles" in provider.calls[0]["prompt"]
    assert "Image noire à 0:41" in provider.calls[0]["prompt"]


class FakeClient:
    def __init__(self, state: str = "ACTIVE") -> None:
        self.generated: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.uploads: list[str] = []
        self.state = SimpleNamespace(name=state)
        self.files = SimpleNamespace(upload=self._upload, get=self._get, delete=self._delete)
        self.models = SimpleNamespace(generate_content=self._generate)

    def _upload(self, *, file: str) -> Any:
        self.uploads.append(file)
        return SimpleNamespace(name=f"files/{len(self.uploads)}", state=self.state)

    def _get(self, *, name: str) -> Any:
        return SimpleNamespace(name=name, state=self.state)

    def _delete(self, *, name: str) -> None:
        self.deleted.append(name)

    def _generate(self, **kwargs: Any) -> Any:
        self.generated.append(kwargs)
        return SimpleNamespace(text="ok", usage_metadata=None)


def _provider(monkeypatch: pytest.MonkeyPatch, client: FakeClient) -> GeminiProvider:
    provider = GeminiProvider(api_key="k")
    monkeypatch.setattr(provider, "_get_client", lambda: client)
    return provider


async def test_analyze_media_default_call_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    client = FakeClient()
    assert await _provider(monkeypatch, client).analyze_media(video, "Décris") == "ok"
    call = client.generated[0]
    assert "config" not in call
    assert [getattr(c, "name", c) for c in call["contents"]] == ["files/1", "Décris"]


async def test_analyze_media_with_images_thinking_and_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video, image = tmp_path / "v.mp4", tmp_path / "i.jpg"
    video.write_bytes(b"v")
    image.write_bytes(b"i")
    client = FakeClient()
    await _provider(monkeypatch, client).analyze_media(
        video, "Contrôle", extra_parts=[("Image à 0:12", image)],
        thinking_mode="medium", response_schema={"type": "object"},
    )  # fmt: skip
    call = client.generated[0]
    assert len(call["contents"]) == 4
    assert call["contents"][1] == "Image à 0:12"
    assert call["contents"][2].inline_data.mime_type == "image/jpeg"
    assert call["config"]["thinking_config"] == {"thinking_budget": 4096}
    assert call["config"]["response_mime_type"] == "application/json"


@pytest.mark.parametrize("model", review.REVIEW_MODELS)
async def test_analyze_media_uses_thinking_level_for_review_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model: str
) -> None:
    """Les modèles Gemini 4 refusent thinking_budget (erreur 400)."""
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    client = FakeClient()
    await _provider(monkeypatch, client).analyze_media(
        video, "Contrôle", model=model, thinking_mode="medium"
    )
    assert client.generated[0]["config"]["thinking_config"] == {"thinking_level": "medium"}


async def test_analyze_media_sends_bytes_inline_on_vertex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Vertex refuse l'envoi de fichiers : la vidéo part dans la requête."""
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    client = FakeClient()
    provider = _provider(monkeypatch, client)
    provider.vertexai = True
    assert await provider.analyze_media(video, "Contrôle", response_schema={}) == "ok"
    sent = client.generated[0]["contents"][0].inline_data
    assert (sent.data, sent.mime_type) == (b"v", "video/mp4")
    assert client.uploads == client.deleted == []


@pytest.mark.parametrize("state", ["FAILED", "PROCESSING"])
async def test_analyze_media_refuses_unready_video_when_structured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    client = FakeClient(state)
    with pytest.raises(RuntimeError):
        await _provider(monkeypatch, client).analyze_media(
            video, "Contrôle", response_schema={"type": "object"}, processing_timeout_s=0
        )
    assert client.generated == []
    assert client.deleted == ["files/1"]


async def test_hung_gemini_is_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Un appel bloqué retiendrait le tour de tous les projets."""

    class Hung:
        async def analyze_media(self, *_: Any, **__: Any) -> str:
            await asyncio.sleep(60)
            return ""

    monkeypatch.setattr(review, "_CALL_TIMEOUT_S", 0.01, raising=False)
    with pytest.raises(ReviewUnavailable):
        await asyncio.wait_for(verdict(Hung(), tmp_path), 2)  # type: ignore[arg-type]


async def test_refusal_overruled_by_second_review_passes(tmp_path: Path) -> None:
    """Un faux refus coûterait une correction complète de Claude."""
    provider = FakeProvider(
        {"verdict": "FAIL", "defects": [GRAVE]}, {"verdict": "PASS", "defects": []}
    )
    result = await verdict(provider, tmp_path)
    assert result.passed is True
    assert len(provider.calls) == 2


async def test_refusal_confirmed_twice_is_refused(tmp_path: Path) -> None:
    provider = FakeProvider(*[{"verdict": "FAIL", "defects": [GRAVE]}] * 2)
    result = await verdict(provider, tmp_path)
    assert (result.passed, result.defects[0].timestamp) == (False, "0:12")


async def test_refusal_stands_if_second_review_impossible(tmp_path: Path) -> None:
    provider = FakeProvider({"verdict": "FAIL", "defects": [GRAVE]}, *["illisible"] * 4)
    assert (await verdict(provider, tmp_path)).passed is False


async def test_pass_needs_a_single_review(tmp_path: Path) -> None:
    provider = FakeProvider({"verdict": "PASS", "defects": [MINOR]})
    assert (await verdict(provider, tmp_path)).passed is True
    assert len(provider.calls) == 1
